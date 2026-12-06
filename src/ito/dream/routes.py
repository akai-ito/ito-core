from typing import cast

from fastapi import APIRouter, Request, status

from ito.dream import dream as reads
from ito.dream.dream import Dreams
from ito.dream.models import Dream, DreamRead
from ito.http.auth import Authorized
from ito.http.deps import StoreDep
from ito.http.problems import problems

router = APIRouter(prefix="/v1", tags=["dream"], dependencies=[Authorized])


def _dreams(request: Request) -> Dreams:
    return cast("Dreams", request.app.state.dreams)


@router.get("/dream", responses=problems(401))
async def read_dream(db: StoreDep) -> DreamRead:
    """Read last night's dream, or the one Kumo is dreaming now, with its steps."""
    return await db.read(reads.read)


@router.post("/dream", status_code=status.HTTP_202_ACCEPTED, responses=problems(401, 409))
async def dream_now(request: Request) -> Dream:
    """Ask Kumo to dream now, outside its time; one dream at a time."""
    return await _dreams(request).dream_now()


@router.post("/dreams/{dream}/seen", responses=problems(401, 404))
async def see_dream(dream: str, request: Request) -> Dream:
    """Say you've seen a dream, so it isn't shown as new."""
    return await _dreams(request).seen(dream)
