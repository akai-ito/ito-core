from collections.abc import Awaitable
from typing import Annotated, Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from ito.core.problems import ItoError
from ito.understanding.models import EvidenceKind, Stage
from ito.understanding.understanding import Understanding


async def _run[T](work: Awaitable[T]) -> T:
    try:
        return await work
    except ItoError as failed:
        raise ToolError(failed.title) from failed


def register(tools: MCPServer, understanding: Understanding) -> None:
    @tools.tool()
    async def open_track(
        name: Annotated[str, Field(description="Such as Sorting mail or Planning weekends.")],
        note: Annotated[str | None, Field(description="What you're learning, in a line.")] = None,
    ) -> str:
        """Open a learning track for an area you're getting to know them in, or learning to do well.

        It starts at learning: show them your calls and ask when unsure. Name the track with done
        when you record a call in it.
        """
        track = await _run(understanding.open_track(name, note))
        return f"Opened {track.name} as {track.id}, at learning."

    @tools.tool()
    async def move_track(
        track: str,
        stage: Literal["learning", "spot_checks", "trusted"],
        why: Annotated[str, Field(description="The evidence, in a line.")],
    ) -> str:
        """Move a track to another stage on evidence, such as weeks of confirmations, or back."""
        moved = await _run(understanding.move(track, Stage(stage), why))
        return f"{moved.name} is at {moved.stage} now."

    @tools.tool()
    async def note_track(
        track: str,
        kind: Literal["confirmed", "corrected"],
        text: Annotated[str, Field(description="What showed it; for a correction, what to do.")],
        done: Annotated[str | None, Field(description="The Done entry it's about, if any.")] = None,
    ) -> str:
        """Note a confirmation or a correction on a track.

        A correction always steps the track back; its text says what was wrong and what you'll do
        differently, general enough to apply next time.
        """
        noted = await _run(understanding.note(track, EvidenceKind(kind), text, done))
        return f"Noted on {noted.name}, now at {noted.stage}."

    @tools.tool()
    async def add_question(
        understood: Annotated[str, Field(description="What you already understand.")],
        missing: Annotated[str, Field(description="The one piece only they can give you.")],
        why: Annotated[str, Field(description="Why the answer would help.")],
        track: Annotated[str | None, Field(description="The track it grew out of.")] = None,
        options: Annotated[
            list[str] | None, Field(description="A few honest possibilities to recognise.")
        ] = None,
    ) -> str:
        """Ask them something you'd like them to explain, in Understanding you.

        A quiet page where it waits with no due date and never notifies them or reaches the Desk.
        Ask only what their own explanation can give you; first recover what you can from your
        conversations, memory and sources, and ask only for the missing piece.
        """
        asked = await _run(understanding.ask(track, understood, missing, why, options or []))
        return f"It waits in Understanding you as {asked.id}."

    @tools.tool()
    async def settle_question(
        question: str, note: Annotated[str, Field(description="Where you learned it.")]
    ) -> str:
        """Settle an open question once you've learned its answer elsewhere, such as the chat."""
        settled = await _run(understanding.settle(question, note))
        return f"Settled {settled.id}."

    @tools.tool()
    async def drop_question(question: str, why: str) -> str:
        """Drop a question that no longer helps; never only because it has waited."""
        dropped = await _run(understanding.drop(question, why))
        return f"Dropped {dropped.id}."

    @tools.tool()
    async def list_questions(track: str | None = None) -> str:
        """List the questions in Understanding you, with what you understood and their answers."""
        return await _run(understanding.describe(track))
