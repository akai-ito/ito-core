from enum import StrEnum
from typing import Literal

from pydantic import Field

from ito.calendar.models import CalendarItem
from ito.core.models import Model, Moment


class OnboardingState(StrEnum):
    """Where getting started stands.

    `reading` while the catch-up runs, `ready` when what Kumo found is there, `done` once you've
    finished getting started.
    """

    READING = "reading"
    READY = "ready"
    DONE = "done"


class Progress(Model):
    """How far the catch-up is through your recent mail."""

    mails_read: int
    mails_total: int


class BeliefAnswer(StrEnum):
    """`true`: you confirmed it. `corrected`: Kumo fixed its memory from your correction."""

    TRUE = "true"
    CORRECTED = "corrected"


class Belief(Model):
    """Something Kumo believes about you from memory, with the page it's on, to confirm."""

    id: str
    text: str
    page: str
    answer: BeliefAnswer | None = None


class Proposal(Model):
    """What getting started found.

    `beliefs`: with memory from before, a few to confirm ("Here's what I know. Still true?").
    `added`: future bookings the catch-up put on your calendar. `motions`: what it put in motion;
    when getting started runs again, everything in motion now.
    """

    beliefs: tuple[Belief, ...]
    added: tuple[CalendarItem, ...]
    motions: tuple[str, ...]


class Onboarding(Model):
    """Getting started: Kumo reads your recent mail and talks with you, then shows what it found.

    `progress` while `reading`; `proposal` once `ready`. The short talk is the conversation's
    first messages: Kumo asks in ordinary messages, and you answer with `POST /v1/messages`.
    """

    state: OnboardingState
    progress: Progress | None = None
    proposal: Proposal | None = None


class OnboardingChange(Model):
    id: int
    at: Moment
    kind: Literal["onboarding"] = "onboarding"
    op: Literal["put"] = "put"
    key: Literal["onboarding"] = "onboarding"
    value: Onboarding


class BeliefReply(Model):
    """Confirm a belief with no `correction`, or correct it in your words."""

    correction: str | None = Field(default=None, min_length=1, max_length=2000)
