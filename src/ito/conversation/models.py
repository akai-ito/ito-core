import re
from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import Field, JsonValue, model_validator

from ito.core.models import Model, Moment
from ito.engine.events import MessageKind, StepKind
from ito.files.models import Attachment

main = "main"


class Role(StrEnum):
    YOU = "you"
    KUMO = "kumo"


class Outcome(StrEnum):
    """How a turn or message ended. Stopped is by you; interrupted is by a server restart."""

    COMPLETED = "completed"
    STOPPED = "stopped"
    INTERRUPTED = "interrupted"
    FAILED = "failed"


class StartedBy(StrEnum):
    """What started a turn. Apps show a starter they don't know as Kumo acting on its own.

    A turn started by anything but you is a message Kumo sent from its background work.
    """

    YOU = "you"
    WAKE_UP = "wake_up"
    MAIL = "mail"
    WORK = "work"


class ThreadState(StrEnum):
    OPEN = "open"
    DONE = "done"


class TurnState(StrEnum):
    RUNNING = "running"
    STOPPING = "stopping"
    ENDED = "ended"


class StepState(StrEnum):
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


class AskState(StrEnum):
    OPEN = "open"
    ANSWERED = "answered"
    CANCELLED = "cancelled"


class Ask(Model):
    """Kumo waiting for your answer.

    Any message you send in its thread while it's open answers it; the options are suggestions.
    """

    id: str
    thread: str
    turn: str
    question: str
    options: tuple[str, ...]
    state: AskState
    answer: str | None
    at: Moment


class Thread(Model):
    """A conversation: the main chat (id `main`), or a side thread about one subject."""

    id: str
    title: str
    state: ThreadState
    started_at: Moment


class Message(Model):
    """Something you or Kumo said. Kumo's say whether they're a note or a reply."""

    id: str
    thread: str
    turn: str | None
    role: Role
    kind: MessageKind | None
    text: str
    at: Moment
    position: int
    outcome: Outcome | None
    attachments: tuple[Attachment, ...] = ()


class Turn(Model):
    """Kumo working on something, with what it's doing now and how it ended."""

    id: str
    thread: str
    started_by: StartedBy
    inputs: tuple[str, ...]
    state: TurnState
    status: str | None
    outcome: Outcome | None
    error: str | None
    started_at: Moment
    ended_at: Moment | None


class Step(Model):
    """One thing Kumo did while working on a turn."""

    id: str
    thread: str
    turn: str
    kind: StepKind
    title: str
    detail: str | None
    facts: dict[str, JsonValue]
    state: StepState
    position: int
    at: Moment


# Why: blank as the spec's pattern \S reads it (JSON Schema's whitespace), so text the spec
# accepts, such as a control character, is never refused as empty.
_blank = re.compile("[\t\n\v\f\r \u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff]*")


class NewMessage(Model):
    model_config = Model.model_config | {
        "json_schema_extra": {
            "description": "Text, attachments, or both: a message says something.",
            "anyOf": [
                {"required": ["text"], "properties": {"text": {"pattern": r"\S"}}},
                {"required": ["attachments"], "properties": {"attachments": {"minItems": 1}}},
            ],
        }
    }

    id: Annotated[
        str,
        Field(
            min_length=1,
            max_length=64,
            description="Made by the app, so sending the same message again changes nothing.",
        ),
    ]
    thread: str = main
    text: Annotated[str, Field(max_length=20_000)] = ""
    attachments: Annotated[
        list[Annotated[str, Field(min_length=1, max_length=64)]],
        Field(default_factory=list, max_length=20, description="Attachments sent first, by id."),
    ]

    @model_validator(mode="after")
    def _says_something(self) -> Self:
        if _blank.fullmatch(self.text) and not self.attachments:
            message = "A message needs text or an attachment."
            raise ValueError(message)
        return self


class NewThread(Model):
    title: Annotated[str, Field(min_length=1, max_length=80)]


class ThreadEdit(Model):
    # Why: FastAPI validates a body after parsing its JSON, where strict mode wants an enum member,
    # not the string JSON carries.
    state: Annotated[ThreadState, Field(strict=False)]


class ThreadsRead(Model):
    threads: tuple[Thread, ...]
    cursor: int


class MessagesRead(Model):
    """A page of a thread, newest last, with the turns and steps of its messages."""

    messages: tuple[Message, ...]
    turns: tuple[Turn, ...]
    steps: tuple[Step, ...]
    more: bool
    cursor: int


class ThreadChange(Model):
    id: int
    at: Moment
    kind: Literal["thread"] = "thread"
    op: Literal["put"] = "put"
    key: str
    value: Thread


class MessagePut(Model):
    id: int
    at: Moment
    kind: Literal["message"] = "message"
    op: Literal["put"] = "put"
    key: str
    value: Message


class MessageAppend(Model):
    """Streamed text added to a message at `offset` (characters already there)."""

    id: int
    at: Moment
    kind: Literal["message"] = "message"
    op: Literal["append"] = "append"
    key: str
    offset: int
    text: str


type MessageChange = Annotated[MessagePut | MessageAppend, Field(discriminator="op")]


class TurnChange(Model):
    id: int
    at: Moment
    kind: Literal["turn"] = "turn"
    op: Literal["put"] = "put"
    key: str
    value: Turn


class AskChange(Model):
    id: int
    at: Moment
    kind: Literal["ask"] = "ask"
    op: Literal["put"] = "put"
    key: str
    value: Ask


class StepChange(Model):
    id: int
    at: Moment
    kind: Literal["step"] = "step"
    op: Literal["put"] = "put"
    key: str
    value: Step
