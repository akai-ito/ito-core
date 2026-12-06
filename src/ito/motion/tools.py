from collections.abc import Awaitable, Callable
from typing import Annotated, Literal

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field, JsonValue

from ito.core.problems import ItoError
from ito.motion.models import MotionOutcome, Salience
from ito.motion.motion import Motions

type Ask = Callable[[Context, str, list[str]], Awaitable[str | None]]
type Here = Callable[[Context], str | None]


async def _run[T](work: Awaitable[T]) -> T:
    try:
        return await work
    except ItoError as failed:
        raise ToolError(failed.title) from failed


def register(tools: MCPServer, motions: Motions, ask: Ask | None, here: Here) -> None:
    @tools.tool()
    async def start_motion(
        kind: Literal["career", "body", "trip", "project", "learning", "other"],
        title: Annotated[str, Field(description="A few words, 60 characters at most.")],
        summary: Annotated[str, Field(description="Your line about where it stands now.")],
        salience: Literal["loud", "normal", "quiet"],
        content: Annotated[
            dict[str, JsonValue],
            Field(description="Its whole content, in its kind's shape, an id on every item."),
        ],
        note: Annotated[str, Field(description="Why you're starting it, in a few words.")],
        context: Context,
    ) -> str:
        """Start something that unfolds over weeks and that they'll come back to.

        A role in their career pipeline (one per role), a training block, a trip, a project,
        something they're learning, or something without a shape yet. Not a one-off event, and
        not small admin, which goes on the Desk and in your plans. Give its whole content once,
        as the things-in-motion skill describes for its kind, with an id on every item, and your
        notes in its notes, never in the summary. A trip needs a cover and a photo for every
        place. It's pinned above their chat until it's done.
        """
        started = await _run(
            motions.start(
                kind, title, summary, Salience(salience), content, note, thread=here(context)
            )
        )
        return f"Started {started.id}, version {started.version}."

    @tools.tool()
    async def change_motion(
        thing: Annotated[str, Field(description="The thing's id, such as mo_…")],
        version: Annotated[int, Field(description="The version read_motion gave you.")],
        changes: Annotated[
            list[dict[str, JsonValue]],
            Field(
                description="Each one of: {set: id, fields: {…}} (the thing's own id sets "
                "title, summary or salience), {add: item, to: list, after?: id}, "
                "{move: id, to?: list, after?: id}, {remove: id}."
            ),
        ],
        note: Annotated[str, Field(description="What changed, in a few words.")],
        context: Context,
    ) -> str:
        """Change a thing you've read, item by item, citing the version read_motion gave you.

        All of a change applies, or none of it. Keep its summary current. When they tell you
        something that ticks an item, such as “booked the Uffizi”, change it here: setting done
        is newer than a tick of theirs, so it wins.
        """
        changed = await _run(motions.change(thing, version, changes, note, thread=here(context)))
        return f"Changed {changed.title}: version {changed.version}."

    @tools.tool()
    async def read_motion(
        thing: str,
        version: Annotated[int | None, Field(description="To read it as it was then.")] = None,
    ) -> str:
        """Read a thing in motion: its content with every id, version, taps and recent changes.

        Read it before you change it.
        """
        return await _run(motions.read(thing, version))

    @tools.tool()
    async def finish_motion(
        thing: str,
        outcome: Literal[
            "achieved", "not_met", "let_go", "merged", "duplicate", "test", "elsewhere"
        ],
        note: str,
        context: Context,
        merged_into: str | None = None,
        summary: str | None = None,
        story: Annotated[
            dict[str, JsonValue] | None,
            Field(description="{happened, learnt: [...], followed?, followed_by?}"),
        ] = None,
    ) -> str:
        """Stop keeping a thing, saying honestly how it ended: ending tracking isn't achieving it.

        It moves to History with its outcome and story, and stops being pinned.
        """
        done = await _run(
            motions.finish(
                thing,
                MotionOutcome(outcome),
                merged_into,
                summary,
                story,
                note,
                thread=here(context),
            )
        )
        return f"{done.title} is done: {outcome}."

    @tools.tool()
    async def reshape_motion(
        thing: str,
        version: int,
        kind: Literal["career", "body", "trip", "project", "learning", "other"],
        content: dict[str, JsonValue],
        note: str,
        context: Context,
        title: str | None = None,
        summary: str | None = None,
    ) -> str:
        """Give a thing a new kind and its whole content in that kind's shape.

        For one in an old kind (training, pursuit, occasion, case), or started in the wrong kind.
        It keeps its id and its history.
        """
        card: dict[str, JsonValue] = {"title": title, "summary": summary}
        shaped = await _run(
            motions.reshape(thing, version, kind, content, card, note, thread=here(context))
        )
        return f"{shaped.title} is a {shaped.kind} now: version {shaped.version}."

    @tools.tool()
    async def restore_motion(thing: str, version: int, note: str, context: Context) -> str:
        """Bring a thing back as it was at an earlier version, as a new change."""
        back = await _run(motions.restore(thing, version, note, thread=here(context)))
        return f"{back.title} is as it was at version {version}, now version {back.version}."

    if ask is None:
        return

    @tools.tool()
    async def forget_motion(thing: str, reason: str, context: Context) -> str:
        """Forget a whole thing, after asking them: this asks for approval and waits.

        To end one that's over, finish it instead.
        """
        answer = await ask(context, f"Forget {thing}? {reason}", ["Forget it", "Keep it"])
        if answer is None or not answer.lower().startswith("forget"):
            return "They kept it."
        await _run(motions.forget(thing))
        return f"Forgot {thing}."
