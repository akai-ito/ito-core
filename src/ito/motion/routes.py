from typing import cast

from fastapi import APIRouter, Request

from ito.http.auth import Authorized
from ito.http.deps import StoreDep
from ito.http.problems import problems
from ito.motion.models import Motion, MotionDetail, MotionsRead, Tap
from ito.motion.motion import Motions
from ito.store.database import cursor

router = APIRouter(prefix="/v1/motion", tags=["motion"], dependencies=[Authorized])


def _motions(request: Request) -> Motions:
    return cast("Motions", request.app.state.motions)


@router.get("", responses=problems(401))
async def list_motion(request: Request, db: StoreDep) -> MotionsRead:
    """List things in motion, active and done, most recently changed first."""
    found = await _motions(request).listed()
    return MotionsRead(motions=tuple(found), cursor=await db.read(cursor))


@router.get("/{motion}", responses=problems(401, 404))
async def read_motion(motion: str, request: Request, db: StoreDep) -> MotionDetail:
    """Read one thing in motion: its content and your taps."""
    motions = _motions(request)
    found = await motions.detail(motion)
    return MotionDetail(
        motion=found.motion,
        content=found.content,
        state=found.state,
        changes=tuple(await motions.changes(motion)),
        cursor=await db.read(cursor),
    )


@router.put("/{motion}/state", responses=problems(400, 401, 404, 422))
async def tap_motion(motion: str, given: Tap, request: Request) -> Motion:
    """Tick an item, or choose for a place; it shows over what Kumo set until Kumo sets it again."""
    return await _motions(request).tap(motion, given)
