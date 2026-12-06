from typing import Annotated, cast

from fastapi import Depends, Request
from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute
from starlette.requests import HTTPConnection

from ito.core.clock import Clock
from ito.core.problems import InvalidError
from ito.store.database import Store


def _store(request: Request) -> Store:
    return cast("Store", request.app.state.store)


def _clock(request: Request) -> Clock:
    return cast("Clock", request.app.state.clock)


StoreDep = Annotated[Store, Depends(_store)]
ClockDep = Annotated[Clock, Depends(_clock)]


def _flat(dependant: Dependant) -> set[str]:
    names = {param.alias for param in dependant.query_params}
    for inner in dependant.dependencies:
        names |= _flat(inner)
    return names


def known_query(connection: HTTPConnection) -> None:
    # Why: a query parameter no route knows is the app's mistake, so it's refused, not ignored.
    # It takes the connection, not a request, so a WebSocket route can open at all.
    route = connection.scope.get("route")
    if not isinstance(route, APIRoute):
        return
    unknown = set(connection.query_params.keys()) - _flat(route.dependant)
    if unknown:
        raise InvalidError(f"Unknown query parameters: {', '.join(sorted(unknown)) or '(empty)'}.")
