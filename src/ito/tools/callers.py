import secrets

from mcp.server.mcpserver import Context
from starlette.requests import Request

from ito.conversation.models import StartedBy
from ito.core.models import Model


class Caller(Model):
    """Who a tool call comes from: a chat thread, or a run of background work."""

    thread: str | None = None
    run: str | None = None
    by: StartedBy = StartedBy.YOU


# Why: each conversation and each run gets its own tool address, so a tool knows who called it
# without trusting anything the model says.
class Callers:
    def __init__(self) -> None:
        self._tokens: dict[str, Caller] = {}
        self._by_caller: dict[Caller, str] = {}

    def token(self, caller: Caller) -> str:
        if caller not in self._by_caller:
            made = secrets.token_urlsafe(16)
            self._tokens[made] = caller
            self._by_caller[caller] = made
        return self._by_caller[caller]

    def find(self, token: str) -> Caller | None:
        return self._tokens.get(token)

    def forget(self, caller: Caller) -> None:
        token = self._by_caller.pop(caller, None)
        if token is not None:
            self._tokens.pop(token, None)


def caller_of(callers: Callers, context: Context) -> Caller | None:
    request = context.request_context.request
    token = request.path_params.get("token", "") if isinstance(request, Request) else ""
    return callers.find(token)
