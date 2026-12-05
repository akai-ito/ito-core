from enum import StrEnum
from typing import Annotated, Literal

from pydantic import Field

from ito.core.models import Model, Moment


class Stage(StrEnum):
    """How far Kumo trusts itself in an area: it shows its calls, spot-checks, or just acts."""

    LEARNING = "learning"
    SPOT_CHECKS = "spot_checks"
    TRUSTED = "trusted"


class EvidenceKind(StrEnum):
    CONFIRMED = "confirmed"
    CORRECTED = "corrected"
    MOVED = "moved"
    ANSWERED = "answered"


class Evidence(Model):
    at: Moment
    kind: EvidenceKind
    text: str
    stage: Stage
    done: str | None = None
    question: str | None = None


class Track(Model):
    """An area Kumo is getting to know you in, such as Sorting mail, with what showed it."""

    id: str
    name: str
    stage: Stage
    since: Moment
    note: str | None
    confirmed: int
    corrected: int
    evidence: tuple[Evidence, ...]


class QuestionState(StrEnum):
    OPEN = "open"
    ANSWERED = "answered"
    SETTLED = "settled"
    DROPPED = "dropped"


class QuestionAnswer(Model):
    """Your answer: options you recognised, your own words, or that none fit or you're not sure."""

    picked: Annotated[
        list[Annotated[str, Field(max_length=200)]], Field(default_factory=list, max_length=10)
    ]
    text: Annotated[str | None, Field(max_length=4_000)] = None
    none_fit: bool = False
    not_sure: bool = False


class Answered(QuestionAnswer):
    at: Moment


class Question(Model):
    """Something Kumo would like you to explain, waiting quietly in Understanding you.

    It never notifies or reaches the Desk; it says what Kumo understands, the missing piece and
    why it would help.
    """

    id: str
    track: str | None
    state: QuestionState
    understood: str
    missing: str
    why: str
    options: tuple[str, ...]
    asked_at: Moment
    changed_at: Moment
    later_at: Annotated[Moment | None, Field(description="When you said not now.")]
    answer: Answered | None
    filed: Annotated[str | None, Field(description="Where Kumo filed what it learnt.")]
    note: str | None


class UnderstandingRead(Model):
    """Understanding you: Kumo's learning tracks and the questions waiting on you."""

    tracks: tuple[Track, ...]
    questions: tuple[Question, ...]
    cursor: int


class TrackChange(Model):
    id: int
    at: Moment
    kind: Literal["track"] = "track"
    op: Literal["put"] = "put"
    key: str
    value: Track


class QuestionChange(Model):
    id: int
    at: Moment
    kind: Literal["question"] = "question"
    op: Literal["put"] = "put"
    key: str
    value: Question
