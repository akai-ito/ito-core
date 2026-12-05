from collections.abc import Awaitable, Callable
from typing import Annotated

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from ito.core.problems import ItoError
from ito.memory.memory import Memory, PageEdit
from ito.memory.pages import Page, replace_lines, replace_passage

writing = "Write it as the memory-style skill says: read the skill first."
gist_guide = (
    "What the page is now, in one line: a journal day's headline, such as “Home from Ljubljana; "
    "Leo's first sub-two”; who someone is to them, such as “Recruiter on the Halcyon process”; "
    "where a project or goal stands; or what anything else is now."
)
learnt_guide = (
    "Only when this change taught you something new about them: one line to them, as “you”, in "
    "your own warm words, such as “Half marathons suit you more than 5Ks.” They read these in Ito "
    "as what you learnt lately. Leave it out when the change only tidies, moves or fixes records, "
    "and never give a guess at their feelings, relationships or motives."
)
circle_guide = (
    "Who they are to them, in a few words you reuse across people, such as family, friends, work "
    "or running club."
)
contact_guide = (
    "People pages only: the uid of their card in Contacts, from ito contacts, which holds the "
    "facts about them, so the page keeps the story."
)

type Ask = Callable[[Context, str, list[str]], Awaitable[str | None]]


async def _run[T](work: Awaitable[T]) -> T:
    try:
        return await work
    except ItoError as failed:
        raise ToolError(failed.title) from failed


def register(tools: MCPServer, memory: Memory, ask: Ask | None) -> None:
    @tools.tool()
    async def recall(
        query: Annotated[str, Field(description="What you're looking for, in a few words.")],
    ) -> str:
        """Search your memory, the pages you keep and past conversations, by words and meaning.

        Use it whenever the person, the people in their life, their plans or their past might
        matter to your answer. Portrait, Now and How to help you are already in your mind.
        """
        return await _run(memory.recall(query))

    @tools.tool()
    async def find_in_memory(
        words: Annotated[
            list[str],
            Field(description="A few distinctive words or phrases, any of which counts."),
        ],
    ) -> str:
        """Find every page that says some words, exactly, with lines numbered and each version.

        Use it when they correct something, before you edit, so every copy is put right.
        """
        return await _run(memory.find(words))

    @tools.tool()
    async def read_page(
        address: Annotated[
            str, Field(description="The page's address, such as memory:people/alex.")
        ],
        version: Annotated[
            str | None, Field(description="An earlier version, from page_history.")
        ] = None,
    ) -> str:
        """Read one page by its address: its front matter, body with line numbers, and version.

        Read a page before you edit it.
        """
        return await _run(memory.read_page(address, version))

    @tools.tool()
    async def edit_page(
        address: str,
        version: Annotated[str, Field(description="The version you read.")],
        note: Annotated[str, Field(description="What this change does, in a few words.")],
        old_text: Annotated[
            str | None, Field(description="The passage to replace, exactly as on the page.")
        ] = None,
        start_line: Annotated[int | None, Field(description="The first line to replace.")] = None,
        end_line: Annotated[int | None, Field(description="The last line to replace.")] = None,
        new_text: Annotated[str, Field(description="What goes in its place, as Markdown.")] = "",
        title: str | None = None,
        gist: Annotated[str | None, Field(description=gist_guide)] = None,
        circle: Annotated[str | None, Field(description=circle_guide)] = None,
        contact: Annotated[str | None, Field(description=contact_guide)] = None,
        began: Annotated[str | None, Field(description="Chapters only: YYYY-MM-DD.")] = None,
        ended: Annotated[
            str | None, Field(description="Chapters only: YYYY-MM-DD, once over.")
        ] = None,
        aliases: list[str] | None = None,
        links: list[str] | None = None,
        learnt: Annotated[str | None, Field(description=learnt_guide)] = None,
    ) -> str:
        """Change a page you've read, citing the version read_page gave you.

        Replace a passage (old_text, there once) with new_text, or lines start_line to end_line.
        An empty new_text removes them. Give title, gist, aliases or links to change those too.
        Write it as the memory-style skill says. Portrait, Now and How to help you are in your
        mind every turn: keep them to what matters now. Never store passwords or tokens.
        """

        def change(page: Page) -> Page:
            body = page.markdown
            if old_text is not None:
                body = replace_passage(body, old_text, new_text)
            elif start_line is not None:
                body = replace_lines(body, start_line, end_line or start_line, new_text)
            given = {
                "title": title,
                "gist": gist,
                "circle": circle,
                "contact": contact,
                "began": began,
                "ended": None if ended == "open" else ended,
            }
            updates: dict[str, object] = {"markdown": body}
            updates |= {key: value for key, value in given.items() if value is not None}
            if aliases is not None:
                updates["aliases"] = tuple(aliases)
            if links is not None:
                updates["links"] = tuple(links)
            return page.model_copy(update=updates)

        return await _run(memory.edit_page(address, version, note, change, learnt))

    @tools.tool()
    async def write_page(
        address: Annotated[str, Field(description="Such as memory:people/alex.")],
        gist: Annotated[str, Field(description=gist_guide)],
        note: Annotated[str, Field(description="What this page is for, in a few words.")],
        body: Annotated[
            str, Field(description="The whole page as Markdown, without front matter.")
        ],
        title: str | None = None,
        circle: Annotated[
            str | None, Field(description="Required on a people page. " + circle_guide)
        ] = None,
        contact: Annotated[str | None, Field(description=contact_guide)] = None,
        began: Annotated[
            str | None, Field(description="Required on a chapter: YYYY-MM-DD.")
        ] = None,
        ended: str | None = None,
        aliases: list[str] | None = None,
        links: list[str] | None = None,
        learnt: Annotated[str | None, Field(description=learnt_guide)] = None,
    ) -> str:
        """Write a page that doesn't exist yet.

        memory:portrait, memory:now, memory:helping-you, or a page on a shelf: memory:people/…,
        memory:groups/…, memory:goals/…, memory:projects/…, memory:places/…, memory:topics/… or
        memory:chapters/…, named with lowercase words and dashes. Write it as the memory-style
        skill says. To change a page that exists, read it and use edit_page. Never store
        passwords or tokens.
        """
        name = address.rsplit("/", 1)[-1].removeprefix("memory:").replace("-", " ")
        given = PageEdit(
            title=title or name.capitalize(),
            gist=gist,
            circle=circle,
            contact=contact,
            began=began,
            ended=ended,
            aliases=tuple(aliases or ()),
            links=tuple(links or ()),
            markdown=body,
            note=note,
            learnt=learnt,
        )
        return await _run(memory.write_page(address, given))

    @tools.tool()
    async def page_history(address: str) -> str:
        """List a page's versions, newest first, with when and what changed, forgotten ones too."""
        return await _run(memory.history(address))

    @tools.tool()
    async def restore_page(
        address: str,
        version: Annotated[str, Field(description="The version to bring back.")],
        note: Annotated[str, Field(description="Why, in a few words.")],
    ) -> str:
        """Bring a page back as it was at an earlier version, forgotten pages included."""
        return await _run(memory.restore(address, version, note))

    @tools.tool()
    async def journal(
        day: Annotated[str, Field(description="The day it's about, as YYYY-MM-DD.")],
        text: Annotated[str, Field(description="The whole entry, as Markdown.")],
        gist: Annotated[str, Field(description="The day in one line, in the first person.")],
        note: Annotated[str, Field(description="What this write changed, in a few words.")],
        links: Annotated[list[str] | None, Field(description="Pages it draws on.")] = None,
        learnt: Annotated[str | None, Field(description=learnt_guide)] = None,
    ) -> str:
        """Write one day's journal entry whole, as their own diary in the first person (“I…”).

        Write it as the memory-style skill says. It replaces what the day said, so read the day
        first and keep everything still true. Something they mentioned later goes into the day it
        happened.
        """
        return await _run(memory.journal(day, text, gist, note, links or [], learnt))

    if ask is None:
        return

    @tools.tool()
    async def forget_page(
        address: str,
        reason: Annotated[str, Field(description="Why it should go, said to them.")],
        context: Context,
    ) -> str:
        """Forget a whole page, after asking them: this asks for approval and waits.

        Use it only when a page shouldn't exist at all; its history stays, so restore_page can
        bring it back.
        """
        answer = await ask(context, f"Forget {address}? {reason}", ["Forget it", "Keep it"])
        if answer is None or not answer.lower().startswith("forget"):
            return "They kept it."
        return await _run(memory.forget(address, reason))
