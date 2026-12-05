from typing import Annotated

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from ito.core.problems import ItoError
from ito.onboarding.onboarding import GettingStarted


def register(tools: MCPServer, started: GettingStarted) -> None:
    @tools.tool()
    async def believe(
        text: Annotated[str, Field(description="Such as “You're training for a sub-20 5K”.")],
        page: Annotated[str, Field(description="The memory page it's on, such as memory:now.")],
    ) -> str:
        """While catching up, name something you believe about them from memory, to check.

        Give the page it's on; they confirm or correct it before you rely on it. A few that
        matter, not every fact.
        """
        try:
            belief = started.believe(text, page)
        except ItoError as failed:
            raise ToolError(failed.title) from failed
        return f"Noted {belief.id} to check with them."
