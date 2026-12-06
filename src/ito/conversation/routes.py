from typing import Annotated

from fastapi import APIRouter, Query, Request, status

from ito.conversation import store
from ito.conversation.models import (
    Message,
    MessagesRead,
    MoveMessage,
    NewMessage,
    NewThread,
    Role,
    Thread,
    ThreadEdit,
    ThreadsRead,
    Turn,
    main,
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


@router.get("/threads", responses=problems(401, 404, 422))
async def list_threads(
    db: StoreDep,
    query: Annotated[
        str,
        Query(
            max_length=200,
            description="Words to look for in a thread's name, line or messages; all must match.",
        ),
    ] = "",
    before: Annotated[
        str | None,
        Query(min_length=1, max_length=64, description="A done thread: the ones older than it."),
    ] = None,
    limit: Annotated[int, Query(ge=1, le=200, description="How many done threads.")] = 50,
) -> ThreadsRead:
    """Every open thread (the main chat first), then done ones newest first, a page at a time."""
    found = await db.read(store.read_threads, query, before, limit)
    if found is None:
        raise NotFoundError("There's no such thread to page from.")
    return found


@router.post("/threads", status_code=status.HTTP_201_CREATED, responses=problems(400, 401, 422))
async def start_thread(new: NewThread, request: Request, db: StoreDep) -> Thread:
    """Start a side thread of your own."""
    thread = _conversation(request).ids.new("th")
    return await db.write(store.start_thread, thread, new.title, by=Role.YOU)


@router.patch("/threads/{thread}", responses=problems(400, 401, 404, 422))
async def edit_thread(thread: str, edit: ThreadEdit, db: StoreDep) -> Thread:
    """Rename a side thread, or mark it done or open again."""
    title = None if edit.title is None else " ".join(edit.title.split())
    edited = await db.write(store.edit_thread, thread, edit.state, by=Role.YOU, title=title)
    if edited is None:
        raise NotFoundError("There's no such thread.")
    return edited


@router.post("/threads/{thread}/seen", responses=problems(401, 404))
async def see_thread(thread: str, db: StoreDep) -> Thread:
    """Say you've seen a thread's news: it's cleared on every app. Replying in it does the same."""
    seen = await db.write(store.see_thread, thread)
    if seen is None:
        raise NotFoundError("There's no such thread.")
    return seen


@router.post("/messages/{message}/move", responses=problems(400, 401, 404, 409, 422))
async def move_message(message: str, move: MoveMessage, db: StoreDep) -> Message:
    """Move a message, yours or Kumo's, into a thread, or back to the main chat.

    It takes the next place in that thread; Kumo hears of it with its next turn there. A message
    a thread hangs from stays in the main chat.
    """
    moved = await db.write(store.move_message, message, move.thread or main)
    if moved is None:
        raise NotFoundError("There's no such message.")
    return moved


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
