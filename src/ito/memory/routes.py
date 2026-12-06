from typing import Annotated, cast

from fastapi import APIRouter, Path, Query, Request
from fastapi.responses import FileResponse

from ito.core.problems import NotFoundError
from ito.http.auth import Authorized
from ito.http.deps import StoreDep
from ito.http.problems import problems
from ito.memory import store
from ito.memory.backup import Backup, Backups
from ito.memory.memory import Memory
from ito.memory.models import (
    ChaptersRead,
    InMindRead,
    LearntRead,
    MemoryChangeDetail,
    MemoryPage,
    PagesRead,
    RecentRead,
    Shelves,
)
from ito.memory.pages import Shelf, media_type_of
from ito.store.database import cursor

router = APIRouter(prefix="/v1/memory", tags=["memory"], dependencies=[Authorized])


def _memory(request: Request) -> Memory:
    return cast("Memory", request.app.state.memory)


@router.get("/in-mind", responses=problems(401))
async def read_in_mind(request: Request, db: StoreDep) -> InMindRead:
    """Portrait, Now and How to help you: the pages Kumo has in mind on every turn."""
    read = await _memory(request).in_mind_pages()
    return read.model_copy(update={"cursor": await db.read(cursor)})


@router.get("/shelves", responses=problems(401))
async def list_shelves(request: Request, db: StoreDep) -> Shelves:
    """Each shelf of Kumo's memory, with how many pages it holds."""
    counts = await _memory(request).shelf_counts()
    return Shelves(shelves=tuple(counts), cursor=await db.read(cursor))


@router.get("/pages", responses=problems(401, 422))
async def list_pages(
    request: Request, db: StoreDep, shelf: Annotated[Shelf, Query(strict=False)]
) -> PagesRead:
    """List the pages on a shelf, most recently changed first."""
    found = await _memory(request).shelf(shelf)
    return PagesRead(pages=tuple(found), cursor=await db.read(cursor))


@router.get("/page", responses=problems(401, 404, 422))
async def read_page(
    request: Request,
    address: Annotated[
        str,
        Query(
            description="Such as memory:people/leo.",
            max_length=200,
            pattern=r"^memory:(portrait|now|helping-you|(people|groups|goals|projects|places|topics|chapters)/[a-z0-9]+(-[a-z0-9]+)*|journal/\d{4}-\d{2}-\d{2})$",
        ),
    ],
) -> MemoryPage:
    """One page of Kumo's memory."""
    return await _memory(request).page(address)


@router.get(
    "/photos/{name}",
    response_class=FileResponse,
    responses={200: {"content": {"image/*": {}}}, **problems(401, 404, 422)},
)
async def read_photo(
    name: Annotated[
        str,
        Path(
            description="A photo's name, from a page's photos.",
            max_length=200,
            pattern=r"^[A-Za-z0-9_-][A-Za-z0-9_.-]*\.[A-Za-z]{3,4}$",
        ),
    ],
    request: Request,
) -> FileResponse:
    """Download a photo a page keeps. Its name comes from its bytes, which never change."""
    found = _memory(request).media(name)
    if found is None:
        message = f"There's no photo {name} in memory."
        raise NotFoundError(message)
    immutable = {"Cache-Control": "private, max-age=31536000, immutable"}
    return FileResponse(found, media_type=media_type_of(name), headers=immutable)


@router.get("/recent", responses=problems(401))
async def recent_changes(request: Request) -> RecentRead:
    """List what changed in memory lately, newest first, with what Kumo learnt."""
    return RecentRead(changes=tuple(await _memory(request).recent()))


@router.get("/changes/{change}", responses=problems(401, 404))
async def read_change(change: str, request: Request) -> MemoryChangeDetail:
    """Show what one change did to its page: the page before and after."""
    return await _memory(request).change(change)


@router.get("/chapters", responses=problems(401))
async def list_chapters(request: Request) -> ChaptersRead:
    """List the chapters of your life, newest first."""
    return ChaptersRead(chapters=tuple(await _memory(request).chapters()))


def _backups(request: Request) -> Backups:
    backups: Backups = request.app.state.kumo.backups
    return backups


@router.get("/backup", responses=problems(401))
async def read_backup(request: Request) -> Backup:
    """Read where memory is backed up, and when it last went.

    While Ito Memory is being installed, reading this looks at GitHub again at once; what changes
    comes as a `backup` change.
    """
    return await _backups(request).read()


@router.post("/backup", responses=problems(401, 409, 502))
async def back_up_memory(request: Request) -> Backup:
    """Back memory up to GitHub, through Ito Memory, Ito's GitHub app.

    Answers with the code to enter on GitHub's page. Once you approve it, GitHub hands the server
    a token, which never reaches the app. The server then finds your private `ito-thread`, or
    makes one, and waits for the app to be installed on just that repository; then memory is
    pushed there after each change. History already there is kept: the server fast-forwards to
    it, and never pushes over changes made on both sides. Connecting again starts over and keeps
    the repository. Refused while memory backs up to a remote set with `ito memory backup`.
    """
    return await _backups(request).connect()


@router.delete("/backup", responses=problems(401))
async def stop_backup(request: Request) -> Backup:
    """Stop backing memory up to GitHub.

    The server forgets its GitHub token and stops pushing. The repository stays on GitHub, and
    memory stays on the server. A remote set with `ito memory backup` is left as it is.
    """
    return await _backups(request).disconnect()


@router.get("/learnt", responses=problems(401))
async def list_learnt(db: StoreDep) -> LearntRead:
    """List what Kumo learnt about you lately, in its own words."""
    return LearntRead(learnt=tuple(await db.read(store.learnt_lines)))
