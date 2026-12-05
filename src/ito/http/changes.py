from collections.abc import AsyncIterator
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request
from fastapi.sse import EventSourceResponse
from pydantic import Field, TypeAdapter

from ito.access.models import AccessChange
from ito.background.models import PauseChange
from ito.calendar.models import CalendarChange
from ito.capabilities.hand import BrowserChange
from ito.capabilities.models import CapabilityChange
from ito.conversation.models import (
    AskChange,
    MessageChange,
    StepChange,
    ThreadChange,
    TurnChange,
)
from ito.core.models import Model
from ito.desk.models import CardChange, DeskLineChange, DoneChange
from ito.dream.models import DreamChange
from ito.files.models import AttachmentChange, FileChange
from ito.health.models import IssueChange
from ito.http.auth import Authorized
from ito.http.deps import StoreDep
from ito.http.problems import problems
from ito.made.models import MadeChange
from ito.memory.backup import BackupChange
from ito.memory.models import PageChange
from ito.motion.models import MotionChange
from ito.onboarding.models import OnboardingChange
from ito.onboarding.onboarding import GettingStarted
from ito.people.people import CircleOrderChange
from ito.places.models import AmbientChange, PlacePut, VisitPut
from ito.push.models import DeviceChange
from ito.settings.models import SettingsChange
from ito.shares.shares import ShareChange
from ito.store import changes
from ito.understanding.models import QuestionChange, TrackChange
from ito.wakeups.models import WakeUpChange

router = APIRouter(tags=["changes"])

page = 500


class Reset(Model):
    """Your cursor can't be followed: fetch state again.

    It's older than the changes kept, or from another database. Follow the changes again from the
    cursor that comes with fresh state.
    """

    kind: Literal["reset"] = "reset"
    newest: int


type Change = Annotated[
    SettingsChange
    | ThreadChange
    | MessageChange
    | TurnChange
    | StepChange
    | AskChange
    | DoneChange
    | CardChange
    | DeskLineChange
    | AmbientChange
    | WakeUpChange
    | IssueChange
    | AccessChange
    | DeviceChange
    | PauseChange
    | PageChange
    | AttachmentChange
    | FileChange
    | MotionChange
    | MadeChange
    | TrackChange
    | QuestionChange
    | DreamChange
    | CapabilityChange
    | CalendarChange
    | PlacePut
    | VisitPut
    | CircleOrderChange
    | ShareChange
    | BackupChange
    | OnboardingChange
    | BrowserChange
    | Reset,
    Field(discriminator="kind"),
]

_change: TypeAdapter[Change] = TypeAdapter(Change)


@router.get(
    "/v1/changes",
    response_class=EventSourceResponse,
    dependencies=[Authorized],
    responses=problems(401, 422),
)
async def follow_changes(
    db: StoreDep,
    request: Request,
    after: Annotated[int, Query(ge=0, description="The cursor from your last read or change.")],
) -> AsyncIterator[Change]:
    """Every change after `after`, oldest first, then each new one as it's committed.

    Each server-sent event's data is one change: `put` (the item's new value), `delete` or
    `append`. A `reset` instead means the cursor can't be followed: fetch state again. A comment
    line is sent after 15 quiet seconds, so the connection is known to be alive.
    """
    # Why: getting started begins when an app first follows what changes, as on a new server.
    started: GettingStarted = request.app.state.kumo.getting_started
    await started.begin()
    # Why: listen before reading the backlog, so nothing committed in between is missed; anything
    # heard twice is skipped by its id.
    async with db.hub.listen() as live:
        kept = await db.read(changes.bounds)
        gone = after < kept.newest and (kept.oldest is None or after < kept.oldest - 1)
        if after > kept.newest or gone:
            yield Reset(newest=kept.newest)
            return
        sent = after
        while bodies := await db.read(changes.after, sent, page):
            for body in bodies:
                change = _change.validate_json(body)
                if isinstance(change, Reset):
                    continue
                yield change
                sent = change.id
            if len(bodies) < page:
                break
        async for heard in live:
            change = _change.validate_python(heard)
            if not isinstance(change, Reset) and change.id > sent:
                yield change
                sent = change.id
