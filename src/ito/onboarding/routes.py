from typing import Annotated, cast

from fastapi import APIRouter, Path, Request

from ito.http.auth import Authorized
from ito.http.problems import problems
from ito.onboarding.models import BeliefReply, Onboarding
from ito.onboarding.onboarding import GettingStarted

router = APIRouter(prefix="/v1/onboarding", tags=["onboarding"], dependencies=[Authorized])


def _started(request: Request) -> GettingStarted:
    return cast("GettingStarted", request.app.state.kumo.getting_started)


@router.get("", responses=problems(401))
async def read_onboarding(request: Request) -> Onboarding:
    """Read how getting started is going.

    The catch-up's progress while Kumo reads, then what it found: beliefs to confirm, bookings it
    added and what it put in motion. Every change comes as an `onboarding` change.
    """
    return await _started(request).state()


@router.post("/done", responses=problems(401))
async def finish_onboarding(request: Request) -> Onboarding:
    """Finish getting started, once the app has shown what Kumo found; again changes nothing."""
    return await _started(request).finish()


@router.post("/replay", responses=problems(401))
async def replay_onboarding(request: Request) -> Onboarding:
    """Run getting started again, to see it.

    Nothing is wiped: accounts already connected stay connected, and the catch-up reads only an
    account that connects now. Without one, Kumo names what it believes from memory, and the
    proposal's `motions` is everything in motion now. Kumo asks its first question again. While
    getting started runs, this changes nothing.
    """
    return await _started(request).replay()


@router.post("/beliefs/{belief}", responses=problems(400, 401, 404, 422))
async def answer_belief(
    belief: Annotated[str, Path(pattern=r"^b_[A-Za-z0-9_-]+$", max_length=64)],
    reply: BeliefReply,
    request: Request,
) -> Onboarding:
    """Confirm a belief, or correct it in your words.

    A correction is Kumo's to make: it fixes its memory in the background, and the belief's
    `answer` follows in an `onboarding` change.
    """
    return await _started(request).answer(belief, reply.correction)
