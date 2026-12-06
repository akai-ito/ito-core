from typing import cast

from fastapi import APIRouter, Request

from ito.http.auth import Authorized
from ito.http.deps import StoreDep
from ito.http.problems import problems
from ito.made.made import MadePages
from ito.made.models import Made, MadeDetail, MadeRead, MadeTick
from ito.store.database import cursor

router = APIRouter(prefix="/v1/made", tags=["made"], dependencies=[Authorized])


def _pages(request: Request) -> MadePages:
    return cast("MadePages", request.app.state.made)


@router.get("", responses=problems(401))
async def list_made(request: Request, db: StoreDep) -> MadeRead:
    """List the pages Kumo made for you, most recently changed first."""
    return MadeRead(made=tuple(await _pages(request).listed()), cursor=await db.read(cursor))


@router.get("/{made}", responses=problems(401, 404))
async def read_made(made: str, request: Request, db: StoreDep) -> MadeDetail:
    """Read one page Kumo made, with what you've ticked."""
    found = await _pages(request).detail(made)
    return MadeDetail(
        made=found.made,
        content=found.content,
        ticks=found.ticks,
        ticked_at=found.ticked_at,
        cursor=await db.read(cursor),
    )


@router.put("/{made}/state", responses=problems(400, 401, 404, 422))
async def tick_made(made: str, given: MadeTick, request: Request) -> Made:
    """Tick an item on a page, or untick it."""
    return await _pages(request).tick(made, given.item, done=given.done)
