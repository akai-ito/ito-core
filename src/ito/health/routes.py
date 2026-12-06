from fastapi import APIRouter

from ito.health import issues
from ito.health.models import IssuesRead
from ito.http.auth import Authorized
from ito.http.deps import StoreDep
from ito.http.problems import problems

router = APIRouter(prefix="/v1/issues", tags=["issues"], dependencies=[Authorized])


@router.get("", responses=problems(401))
async def list_issues(db: StoreDep) -> IssuesRead:
    """What's wrong now and needs you, each with what to do about it."""
    return await db.read(issues.read)
