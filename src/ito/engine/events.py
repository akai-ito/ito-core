from enum import StrEnum
from typing import Annotated, Literal

from pydantic import Field, JsonValue

from ito.core.models import Model


class MessageKind(StrEnum):
    """A note is a line Kumo writes while working; a reply is its answer."""

    NOTE = "note"
    REPLY = "reply"


class StepKind(StrEnum):
    """What Kumo did while working. Apps show the title of a kind they don't know."""

    THINKING = "thinking"
    WEB_SEARCH = "web_search"
    COMMAND = "command"
    FILE_CHANGE = "file_change"
    TOOL = "tool"
    PLAN = "plan"
    WAIT = "wait"
    IMAGE_VIEW = "image_view"
    COMPACTING = "compacting"


class Input(Model):
    message: str
    text: str


class TextStarted(Model):
    type: Literal["text.started"] = "text.started"
    kind: MessageKind


class Text(Model):
    type: Literal["text"] = "text"
    text: str


class TextEnded(Model):
    type: Literal["text.ended"] = "text.ended"


class StepStarted(Model):
    type: Literal["step.started"] = "step.started"
    key: str
    kind: StepKind
    title: str
    detail: str | None = None
    facts: dict[str, JsonValue] = Field(default_factory=dict)


class StepUpdated(Model):
    type: Literal["step.updated"] = "step.updated"
    key: str
    detail: str | None = None
    facts: dict[str, JsonValue] = Field(default_factory=dict)


class StepEnded(Model):
    type: Literal["step.ended"] = "step.ended"
    key: str
    failed: bool = False


class Progress(Model):
    type: Literal["progress"] = "progress"
    label: str


class InputRead(Model):
    type: Literal["input.read"] = "input.read"
    message: str


class Stopped(Model):
    type: Literal["stopped"] = "stopped"


class Failed(Model):
    type: Literal["failed"] = "failed"
    error: str


type EngineEvent = Annotated[
    TextStarted
    | Text
    | TextEnded
    | StepStarted
    | StepUpdated
    | StepEnded
    | Progress
    | InputRead
    | Stopped
    | Failed,
    Field(discriminator="type"),
]
