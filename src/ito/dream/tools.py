import datetime as dt
from typing import Annotated, Literal

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from ito.core.models import Model
from ito.core.problems import ItoError
from ito.dream.dream import Dreams
from ito.dream.models import DreamLine, LineGroup
from ito.tools.callers import Callers, caller_of


class LineInput(Model):
    group: Literal["planned", "tidied", "noticed", "saved"]
    text: str
    page: str | None = None
    wake_up: str | None = None
    event: str | None = None
    message: str | None = None
    done: str | None = None


def _run_of(callers: Callers, context: Context) -> str | None:
    caller = caller_of(callers, context)
    return None if caller is None else caller.run


def register(tools: MCPServer, dreams: Dreams, callers: Callers, *, work: bool) -> None:
    @tools.tool()
    async def note_day(
        text: Annotated[str, Field(description="Short and plain; their own words exactly.")],
        yours: Annotated[bool, Field(description="True for your own observation.")] = False,
        day: Annotated[
            str | None, Field(description="The day it happened, YYYY-MM-DD, if not today.")
        ] = None,
    ) -> str:
        """Keep a note for tonight's dream, when you'll write the day's journal in their voice.

        Note what happens in their life as it comes up, from anywhere: a moment, someone they
        saw, how a thing went, big news in their mail, a photo of a moment. Their own words go in
        exactly as they said them. Never admin, and never your guess at their feelings.
        """
        try:
            when = None if day is None else dt.date.fromisoformat(day)
        except ValueError:
            message = f"{day} isn't a day, such as 2026-12-04."
            raise ToolError(message) from None
        noted = await dreams.note(text, when, yours=yours)
        return f"Noted for {noted.isoformat()}."

    if not work:
        return

    @tools.tool()
    async def record_dream(
        headline: Annotated[str, Field(description="The night in one line.")],
        lines: Annotated[list[LineInput], Field(description="A few short lines, each in a group.")],
        context: Context,
    ) -> str:
        """Leave the record of this dream: a headline for the night and short lines.

        Each line is in one group (planned, tidied, noticed or saved) and points at what it
        changed, by page address, wake-up id, your block's uid or message id, so they can open it,
        and at the Done entry you recorded for it (done), so they can undo it.
        Calling it again replaces the lines.
        """
        run = _run_of(callers, context)
        if run is None:
            message = "record_dream is for a dream."
            raise ToolError(message)
        given = [
            DreamLine(**line.model_dump(exclude={"group"}), group=LineGroup(line.group))
            for line in lines
        ]
        try:
            recorded = await dreams.record(run, headline, given)
        except ItoError as failed:
            raise ToolError(failed.title) from failed
        return f"Recorded the dream: {recorded.headline}, {len(recorded.lines)} lines."
