from typing import Annotated, cast

from fastapi import APIRouter, Query, Request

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
from ito.memory.pages import Shelf
from ito.store.database import cursor

router = APIRouter(prefix="/v1/memory", tags=["memory"], dependencies=[Authorized])


def _memory(request: Request) -> Memory:
    return cast("Memory", request.app.state.memory)


@router.get("/in-mind", responses=problems(401))
async def in_mind(request: Request, db: StoreDep) -> InMindRead:
    """Portrait, Now and How to help you: the pages Kumo has in mind on every turn."""
    read = await _memory(request).in_mind_pages()
    return read.model_copy(update={"cursor": await db.read(cursor)})


@router.get("/shelves", responses=problems(401))
async def shelves(request: Request, db: StoreDep) -> Shelves:
    """Each shelf of Kumo's memory, with how many pages it holds."""
    counts = await _memory(request).shelf_counts()
    return Shelves(shelves=tuple(counts), cursor=await db.read(cursor))


@router.get("/pages", responses=problems(401, 422))
async def pages(
    request: Request, db: StoreDep, shelf: Annotated[Shelf, Query(strict=False)]
) -> PagesRead:
    """List the pages on a shelf, most recently changed first."""
    found = await _memory(request).shelf(shelf)
    return PagesRead(pages=tuple(found), cursor=await db.read(cursor))


@router.get("/page", responses=problems(401, 404, 422))
async def page(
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


@router.get("/recent", responses=problems(401))
async def recent(request: Request) -> RecentRead:
    """List what changed in memory lately, newest first, with what Kumo learnt."""
    return RecentRead(changes=tuple(await _memory(request).recent()))


@router.get("/changes/{change}", responses=problems(401, 404))
async def change(change: str, request: Request) -> MemoryChangeDetail:
    """Show what one change did to its page: the page before and after."""
    return await _memory(request).change(change)


@router.get("/chapters", responses=problems(401))
async def chapters(request: Request) -> ChaptersRead:
    """List the chapters of your life, newest first."""
    return ChaptersRead(chapters=tuple(await _memory(request).chapters()))


@router.get("/backup", responses=problems(401))
async def backup(request: Request) -> Backup:
    """Read where memory is backed up, and when it last went."""
    backups: Backups = request.app.state.kumo.backups
    return await backups.read()


@router.get("/learnt", responses=problems(401))
async def learnt(db: StoreDep) -> LearntRead:
    """List what Kumo learnt about you lately, in its own words."""
    return LearntRead(learnt=tuple(await db.read(store.learnt_lines)))
