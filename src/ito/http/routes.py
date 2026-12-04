"""Discovery, what the server is, and whether it's alive and ready."""

import asyncio
from typing import Literal

from fastapi import APIRouter, Request

from ito import __version__
from ito.core.models import Model
from ito.core.problems import UnavailableError
from ito.http.auth import Authorized
from ito.http.deps import StoreDep
from ito.http.problems import problems
from ito.store.database import Tx

protocol = "1.0"

router = APIRouter()


class Discovery(Model):
    product: Literal["ito"] = "ito"
    protocol: list[str]


class ServerInfo(Model):
    name: str
    version: str
    protocol: str


class Live(Model):
    status: Literal["live"] = "live"


class Ready(Model):
    status: Literal["ready"] = "ready"


@router.get("/.well-known/ito", tags=["connect"])
async def discover() -> Discovery:
    """Say which protocol versions this server speaks.

    Open to anyone, so an app can tell, before sending its token, whether it or the server needs
    updating.
    """
    return Discovery(protocol=[protocol])


@router.get("/v1/server", tags=["connect"], dependencies=[Authorized], responses=problems(401))
async def server(request: Request) -> ServerInfo:
    """Say what this server is: its name, Ito's version and the protocol it speaks."""
    return ServerInfo(name=request.app.state.config.name, version=__version__, protocol=protocol)


@router.get("/v1/health/live", tags=["health"])
async def live() -> Live:
    """Answer if the server is running and its event loop responds.

    Needs no token and no database.
    """
    return Live()


def _nothing(_: Tx) -> None:
    return None


@router.get("/v1/health/ready", tags=["health"], responses=problems(503))
async def ready(db: StoreDep) -> Ready:
    """Answer if the server can do its work.

    A write through the database thread must come back within two seconds.
    """
    try:
        async with asyncio.timeout(2):
            await db.write(_nothing)
    except TimeoutError:
        raise UnavailableError("The database didn't answer within two seconds.") from None
    return Ready()
