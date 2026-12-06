from enum import StrEnum
from typing import Annotated, Literal

from pydantic import Field, JsonValue

from ito.core.models import Model, Moment


class Salience(StrEnum):
    """How much a thing in motion matters to you now, so the app knows how loud to show it."""

    LOUD = "loud"
    NORMAL = "normal"
    QUIET = "quiet"


class MotionStatus(StrEnum):
    ACTIVE = "active"
    DONE = "done"


class MotionOutcome(StrEnum):
    """How a thing ended, said honestly: ending tracking isn't achieving it."""

    ACHIEVED = "achieved"
    NOT_MET = "not_met"
    LET_GO = "let_go"
    MERGED = "merged"
    DUPLICATE = "duplicate"
    TEST = "test"
    ELSEWHERE = "elsewhere"


class Motion(Model):
    """Something unfolding over weeks that you come back to: a role, training, a trip, a project.

    Its content, by kind, follows the motion schema (`motion.schema.json`); your taps are its
    state. Active ones are pinned above the chat.
    """

    id: str
    kind: str
    title: str
    summary: str
    status: MotionStatus
    pinned: bool
    salience: Salience
    version: int
    started_at: Moment
    changed_at: Moment
    done_at: Moment | None
    outcome: MotionOutcome | None
    merged_into: str | None
    position: Annotated[
        int | None,
        Field(description="The main-chat message Kumo was answering when it started it."),
    ]


class WhatChanged(Model):
    """One entry of a thing's "What changed": a version, with Kumo's note on it."""

    version: int
    at: Moment
    note: Annotated[str, Field(examples=["Booked the Uffizi, 8:15 Saturday"])]
    position: Annotated[
        int | None,
        Field(description="The main-chat message Kumo was answering when it made the change."),
    ]


class MotionDetail(Model):
    motion: Motion
    content: dict[str, JsonValue]
    state: dict[str, JsonValue]
    changes: Annotated[
        tuple[WhatChanged, ...], Field(description="The 20 newest changes, newest first.")
    ]
    cursor: int


class MotionsRead(Model):
    motions: tuple[Motion, ...]
    cursor: int


class Tap(Model):
    """Your tap on an item: a tick (`done`) or a choice for a place (`status`); null clears it."""

    list: Annotated[str, Field(min_length=1, max_length=40, examples=["todo", "places"])]
    item: Annotated[str, Field(min_length=1, max_length=80)]
    done: bool | None = None
    status: Literal["shortlisted", "picked", "passed"] | None = None


class MotionPut(Model):
    id: int
    at: Moment
    kind: Literal["motion"] = "motion"
    op: Literal["put"] = "put"
    key: str
    value: Motion


class MotionDelete(Model):
    id: int
    at: Moment
    kind: Literal["motion"] = "motion"
    op: Literal["delete"] = "delete"
    key: str


type MotionChange = Annotated[MotionPut | MotionDelete, Field(discriminator="op")]
