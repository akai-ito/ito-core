from collections.abc import Awaitable, Callable
from typing import Annotated

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field, JsonValue

from ito.core.problems import ItoError
from ito.made.made import MadePages
from ito.made.models import Picture

type Ask = Callable[[Context, str, list[str]], Awaitable[str | None]]
type Here = Callable[[Context], str | None]


async def _run[T](work: Awaitable[T]) -> T:
    try:
        return await work
    except ItoError as failed:
        raise ToolError(failed.title) from failed


def register(tools: MCPServer, pages: MadePages, ask: Ask | None, here: Here) -> None:
    @tools.tool()
    async def make_made_page(
        title: str,
        summary: Annotated[str, Field(description="A line saying what it is.")],
        content: Annotated[
            dict[str, JsonValue],
            Field(description="{intro?, check?, sections: [{id, title, items: [{id, title}]}]}"),
        ],
        context: Context,
        cover: Annotated[
            Picture | None, Field(description="A real photo, kept with keep_image.")
        ] = None,
        for_day: Annotated[str | None, Field(description="The day it's for, YYYY-MM-DD.")] = None,
    ) -> str:
        """Make a page for a rich, lasting answer they'll come back to.

        Such as a gallery guide, a menu pick, a day's plan or a comparison of roles: sections that
        fold, things to tick, pictures. Then reply in a few sentences naming it. It sits on their
        Made shelf, and you keep it current. Give it a cover: a real photo that fits it, found on
        the web and kept with keep_image first.
        """
        made = await _run(pages.make(title, summary, content, cover, for_day, here(context)))
        return f"Made {made.id}, version {made.version}."

    @tools.tool()
    async def change_made_page(
        page: Annotated[str, Field(description="The page's id, such as md_…")],
        version: int,
        note: Annotated[str, Field(description="What changed, shown on the page.")],
        title: str | None = None,
        summary: str | None = None,
        content: Annotated[
            dict[str, JsonValue] | None,
            Field(description="The whole content, keeping the ids of what stays."),
        ] = None,
        cover: Picture | None = None,
    ) -> str:
        """Keep a page you made current, when the world or their plans change, or they ask.

        Read it first and give the version you read. It never notifies them: when they need to
        know, message them too.
        """
        updates: dict[str, JsonValue] = {"title": title, "summary": summary}
        if cover is not None:
            updates["cover"] = cover.model_dump(exclude_none=True)
        made = await _run(pages.change(page, version, note, updates, content))
        return f"Changed {made.title}: version {made.version}."

    @tools.tool()
    async def read_made_page(
        page: Annotated[str | None, Field(description="Left out, every page you've made.")] = None,
    ) -> str:
        """Read a page you made: its content with every id, its version, what they've ticked."""
        return await _run(pages.read(page))

    if ask is None:
        return

    @tools.tool()
    async def forget_made_page(page: str, reason: str, context: Context) -> str:
        """Take a page off their Made shelf for good, after asking them. Only when they ask."""
        answer = await ask(
            context, f"Take {page} off your Made shelf? {reason}", ["Yes", "Keep it"]
        )
        if answer is None or not answer.lower().startswith("yes"):
            return "They kept it."
        await _run(pages.forget(page))
        return f"Took {page} off their Made shelf."
