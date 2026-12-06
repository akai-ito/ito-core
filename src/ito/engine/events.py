from datetime import datetime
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


class Effort(StrEnum):
    """How hard the model thinks before answering, from not at all to as hard as it can."""

    NONE = "none"
    MINIMAL = "minimal"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    XHIGH = "xhigh"
    MAX = "max"
    ULTRA = "ultra"


class AgentAccount(Model):
    """How the engine is signed in: a ChatGPT plan, an API key, or another provider."""

    kind: Literal["chatgpt", "api_key", "other"]
    plan: Annotated[str | None, Field(examples=["plus"])]
    email_domain: Annotated[
        str | None, Field(description="Only the domain of the account's email address.")
    ]


class AgentAbout(Model):
    """The model Kumo last ran on, and how its engine is signed in, as of its last session."""

    model: Annotated[str | None, Field(description="Absent until Kumo has run once.")]
    account: AgentAccount | None


class ModelOption(Model):
    """A model the engine can run, with the efforts it supports."""

    id: str
    name: str
    description: str
    efforts: tuple[Effort, ...]
    default_effort: Effort
    default: bool


class TurnContext(Model):
    instructions: str
    in_mind: str
    now: str
    model: str | None
    effort: Effort | None
    tools: str | None
    full_access: bool = False
    compact_limit: int | None = None
    cli: str | None = None


class Input(Model):
    message: str
    text: str
    images: tuple[str, ...] = ()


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
    limited: bool = False
    resets_at: datetime | None = None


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
