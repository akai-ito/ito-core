from typing import cast

from fastapi import APIRouter, Request

from ito.http.auth import Authorized
from ito.http.deps import StoreDep
from ito.http.problems import problems
from ito.understanding import understanding as reads
from ito.understanding.models import Question, QuestionAnswer, UnderstandingRead
from ito.understanding.understanding import Understanding

router = APIRouter(prefix="/v1/understanding", tags=["understanding"], dependencies=[Authorized])


def _understanding(request: Request) -> Understanding:
    return cast("Understanding", request.app.state.understanding)


@router.get("", responses=problems(401))
async def read_understanding(db: StoreDep) -> UnderstandingRead:
    """Read Understanding you: Kumo's learning tracks and its questions for you."""
    return await db.read(reads.read)


@router.post("/questions/{question}/answer", responses=problems(400, 401, 404, 409, 422))
async def answer_question(question: str, given: QuestionAnswer, request: Request) -> Question:
    """Answer a question; Kumo files what it learnt, in the background."""
    return await _understanding(request).answer(question, given)


@router.post("/questions/{question}/not-now", responses=problems(401, 404))
async def not_now(question: str, request: Request) -> Question:
    """Leave a question for later; it stays, lower down."""
    return await _understanding(request).not_now(question)
