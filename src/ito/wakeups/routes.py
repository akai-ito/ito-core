from typing import cast

from fastapi import APIRouter, Request, status

from ito.http.auth import Authorized
from ito.http.deps import StoreDep
from ito.http.problems import problems
from ito.wakeups import store
from ito.wakeups.models import Skipped, WakeUp, WakeUpEdit, WakeUpsRead
from ito.wakeups.wakeups import WakeUps

router = APIRouter(prefix="/v1/wake-ups", tags=["wake-ups"], dependencies=[Authorized])


def _wake_ups(request: Request) -> WakeUps:
    return cast("WakeUps", request.app.state.wake_ups)


@router.get("", responses=problems(401))
async def list_wake_ups(db: StoreDep) -> WakeUpsRead:
    """Every wake-up, soonest first."""
    return await db.read(store.read)


@router.patch("/{wake_up}", responses=problems(400, 401, 404, 422))
async def change_wake_up(wake_up: str, edit: WakeUpEdit, request: Request) -> WakeUp:
    """Move a wake-up, change how it repeats, or what it's for."""
    return await _wake_ups(request).change(wake_up, edit)


@router.delete("/{wake_up}", status_code=status.HTTP_204_NO_CONTENT, responses=problems(401, 404))
async def cancel_wake_up(wake_up: str, request: Request) -> None:
    """Cancel a wake-up; a repeating one with every time to come."""
    await _wake_ups(request).drop(wake_up)


@router.post("/{wake_up}/skip", responses=problems(401, 404, 422))
async def skip_wake_up(wake_up: str, request: Request) -> Skipped:
    """Skip a repeating wake-up's next time; it comes back at the one after, or goes."""
    return Skipped(wake_up=await _wake_ups(request).skip(wake_up))
