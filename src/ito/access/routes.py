from typing import cast

from fastapi import APIRouter, Request

from ito.access import store
from ito.access.models import Access, AccessEdit, Mode
from ito.desk.desk import Desk
from ito.desk.models import NewDone
from ito.http.auth import Authorized
from ito.http.deps import StoreDep
from ito.http.problems import problems

router = APIRouter(prefix="/v1/access", tags=["access"], dependencies=[Authorized])


@router.get("", responses=problems(401))
async def get_access(db: StoreDep) -> Access:
    """How much of the machine Kumo can change."""
    return await db.read(store.current)


@router.put("", responses=problems(400, 401, 422))
async def put_access(edit: AccessEdit, db: StoreDep, request: Request) -> Access:
    """Give Kumo full access, or put it back in its sandbox, from its next turn.

    Each change is noted in Kumo's work. Apps ask for Face ID before turning it on.
    """
    changed = await db.write(store.change, edit.mode)
    if changed is None:
        return await db.read(store.current)
    desk = cast("Desk", request.app.state.desk)
    if changed.mode is Mode.FULL:
        text = "Full access on: Kumo runs without its sandbox from its next turn"
        reason = "You turned it on in Settings"
    else:
        text = "Full access off: Kumo's back in its sandbox from its next turn"
        reason = "You turned it off in Settings"
    await desk.add_done(NewDone(text=text, reason=reason))
    return changed
