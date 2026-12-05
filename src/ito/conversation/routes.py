from typing import Annotated

from fastapi import APIRouter, Query, Request, status

from ito.conversation import store
from ito.conversation.models import (
    Message,
    MessagesRead,
    NewMessage,
    NewThread,
    Thread,
    ThreadEdit,
    ThreadsRead,
    Turn,
)
from ito.conversation.turns import Conversation
from ito.core.problems import NotFoundError
from ito.http.auth import Authorized
from ito.http.deps import StoreDep
from ito.http.problems import problems

router = APIRouter(prefix="/v1", tags=["conversation"], dependencies=[Authorized])


def _conversation(request: Request) -> Conversation:
    conversation: Conversation = request.app.state.conversation
    return conversation


@router.post(
    "/messages", status_code=status.HTTP_202_ACCEPTED, responses=problems(400, 401, 404, 422)
)
async def send_message(new: NewMessage, request: Request) -> Message:
    """Send a message. Kumo starts a turn on it, or takes it into the turn it's working on."""
    return await _conversation(request).send(new)


@router.get("/threads", responses=problems(401))
async def list_threads(db: StoreDep) -> ThreadsRead:
    """Every thread: the main chat and the side threads."""
    return await db.read(store.read_threads)


@router.post("/threads", status_code=status.HTTP_201_CREATED, responses=problems(400, 401, 422))
async def start_thread(new: NewThread, request: Request, db: StoreDep) -> Thread:
    """Start a side thread of your own."""
    return await db.write(store.start_thread, _conversation(request).ids.new("th"), new.title)


@router.patch("/threads/{thread}", responses=problems(400, 401, 404, 422))
async def edit_thread(thread: str, edit: ThreadEdit, db: StoreDep) -> Thread:
    """Mark a side thread done, or open it again."""
    edited = await db.write(store.edit_thread, thread, edit.state)
    if edited is None:
        raise NotFoundError("There's no such thread.")
    return edited


@router.get("/threads/{thread}/messages", responses=problems(401, 404, 422))
async def read_messages(
    thread: str,
    db: StoreDep,
    before: Annotated[
        int | None, Query(ge=1, description="A position: the messages before it.")
    ] = None,
) -> MessagesRead:
    """Read a page of a thread's messages, newest last, with their turns and steps."""
    found = await db.read(store.read_messages, thread, before)
    if found is None:
        raise NotFoundError("There's no such thread.")
    return found


@router.post("/turns/{turn}/stop", responses=problems(401, 404))
async def stop_turn(turn: str, request: Request) -> Turn:
    """Stop a turn. It ends within five seconds, however the engine is doing."""
    return await _conversation(request).stop(turn)


@router.post(
    "/turns/{turn}/retry", status_code=status.HTTP_202_ACCEPTED, responses=problems(401, 404, 409)
)
async def retry_turn(turn: str, request: Request) -> Turn:
    """Try a failed turn again, as a new turn on the same messages."""
    return await _conversation(request).retry(turn)
