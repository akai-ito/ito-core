from typing import Annotated, Literal

from mcp.server.mcpserver import Context, MCPServer
from pydantic import Field
from starlette.requests import Request

from ito.conversation import store
from ito.conversation.models import ThreadState
from ito.conversation.turns import Conversation
from ito.core.problems import ItoError


def _thread(conversation: Conversation, context: Context) -> str:
    request = context.request_context.request
    token = request.path_params.get("token", "") if isinstance(request, Request) else ""
    thread = conversation.thread_for(token)
    if thread is None:
        message = "This tool address doesn't belong to a conversation."
        raise PermissionError(message)
    return thread


def build(conversation: Conversation) -> MCPServer:
    tools = MCPServer("ito")

    @tools.tool()
    async def ask(
        question: Annotated[str, Field(description="One question only they can answer.")],
        options: Annotated[
            list[str], Field(description="Two to four short answers to tap; they can also type.")
        ],
        context: Context,
    ) -> str:
        """Ask them and wait for their answer: whatever they send next in this thread."""
        thread = _thread(conversation, context)
        try:
            answer = await conversation.ask(thread, question, options)
        except ItoError as problem:
            return problem.title
        return "They stopped before answering." if answer is None else f"They answered: {answer}"

    @tools.tool()
    async def start_thread(
        title: Annotated[str, Field(description="A short name for the subject.", max_length=80)],
        context: Context,
    ) -> str:
        """Move their message out of the main chat into a side thread of its own, which answers it.

        Call it before you say anything; this turn ends and the side thread takes over.
        """
        thread = _thread(conversation, context)
        try:
            side = await conversation.branch(thread, title)
        except ItoError as problem:
            return problem.title
        return f'Moved into the side thread "{side.title}" ({side.id}); you answer there.'

    @tools.tool()
    async def update_thread(
        state: Literal["open", "done"],
        context: Context,
        thread: Annotated[str | None, Field(description="Left out, the thread you're in.")] = None,
    ) -> str:
        """Mark a side thread done once its subject is settled, or open it again."""
        target = thread or _thread(conversation, context)
        updated = await conversation.store.write(store.edit_thread, target, ThreadState(state))
        return "There's no such thread." if updated is None else f"{updated.title} is {state}."

    return tools
