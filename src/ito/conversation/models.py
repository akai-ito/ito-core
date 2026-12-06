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


class AskOption(Model):
    """A suggested answer: its label is what's sent as your message when you tap it."""

    label: str
    description: Annotated[str | None, Field(description="A small line under it.")] = None
    acts: Annotated[
        bool, Field(description="The option that goes ahead, drawn filled like Send.")
    ] = False


class Ask(Model):
    """Kumo waiting for your answer.

    Any message you send in its thread while it's open answers it; the options are suggestions.
    """

    id: str
    thread: str
    turn: str
    question: str
    options: tuple[AskOption, ...]
    preview: Annotated[
        str | None, Field(description="A draft in Markdown, such as an email, shown above.")
    ] = None
    attachments: Annotated[
        tuple[Attachment, ...], Field(description="What would be made public if you agree.")
    ] = ()
    allows_text: Annotated[
        bool, Field(description="Whether typing your own answer is offered too.")
    ] = True
    state: AskState
    answer: str | None
    at: Moment


class ThreadNews(Model):
    """Something Kumo said in a thread that you haven't seen yet."""

    message: str
    text: Annotated[str, Field(description="Its first line, Markdown stripped, at most 200.")]
    at: Moment


class ThreadDone(Model):
    """Who marked a thread done, and when."""

    at: Moment
    by: Role


class Thread(Model):
    """A conversation: the main chat (id `main`), or a side thread about one subject.

    A thread you start by replying or with `new_thread` carries your first words as its title
    until Kumo names it, just after its first answer. Any message you send in a done thread opens
    it again. The main chat's own `replies` and `last_at` aren't sent as changes.
    """

    id: str
    title: str
    state: ThreadState
    started_at: Moment
    by: Annotated[Role, Field(description="Who started it.")]
    position: Annotated[
        int,
        Field(
            description="Where its line sits in the main chat: after the main chat's message at "
            "this position. It moves on when Kumo comes back to it with something new."
        ),
    ]
    replies: Annotated[int, Field(description="Its messages, yours and Kumo's, notes aside.")]
    last_at: Annotated[Moment, Field(description="When its newest message began.")]
    done: Annotated[ThreadDone | None, Field(description="Who marked it done, while it is.")]
    picture: Annotated[str | None, Field(description="Its first photo's attachment id.")]
    page: Annotated[bool, Field(description="It holds a page Kumo made.")]
    anchor: Annotated[
        str | None,
        Field(description="The main chat's message it hangs from, when you started it by reply."),
    ] = None
    result: Annotated[
        str | None,
        Field(description="Kumo's one line on where it stands or how it ended."),
    ] = None
    news: Annotated[
        ThreadNews | None,
        Field(description="Kumo's latest unseen word here; cleared when you see it or reply."),
    ] = None


class SharedLink(Model):
    """A link you shared, with what the server read from the page, to show as a card."""

    url: str
    title: str | None = None
    description: Annotated[
        str | None, Field(description="The page's summary of itself, for link previews.")
    ] = None
    site: Annotated[str | None, Field(description="The site's name, or else its host.")] = None


class Shared(Model):
    """What you shared from the share sheet besides your note and its photos and files."""

    link: SharedLink | None = None
    text: Annotated[
        str | None, Field(description="Text you shared from another app, as it came.")
    ] = None


class Quote(Model):
    """The message you replied to inside a thread, and a line of it to show above yours."""

    message: str
    text: Annotated[str, Field(description="A line of it, at most 200 characters.")]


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
    quotes: Annotated[
        Quote | None, Field(description="Yours only: in a thread, the message you replied to.")
    ] = None
    done: Annotated[
        str | None, Field(description="Yours only: the Done entry this message replies to.")
    ] = None
    share: Annotated[
        Shared | None,
        Field(description="Yours only: on a share, what you shared besides your note (`text`)."),
    ] = None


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
    facts: Annotated[
        dict[str, JsonValue],
        Field(
            description="What it did, in main's Step names where the engine says: command "
            "(command, cwd, actions, exit_code, output, duration_ms), tool (tool, arguments, "
            "capability, operation, url, duration_ms), web_search (query, queries, url, pattern, "
            "results), file_change (files), thinking (summary, heading), plan (explanation, "
            "items), image_view (path)."
        ),
    ]
    state: StepState
    position: int
    at: Moment


# Why: blank as the spec's pattern \S reads it (JSON Schema's whitespace), so text the spec
# accepts, such as a control character, is never refused as empty.
_space = r"[\t\n\v\f\r \u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff]"
_blank = re.compile(f"{_space}*")
# Why: one to five words, split where JSON Schema's \s would, written out so the spec, Pydantic's
# regex and Python's read it alike.
_words = f"^{_space}*[^{_space[1:-1]}]+(?:{_space}+[^{_space[1:-1]}]+){{0,4}}{_space}*$"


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
    reply_to: Annotated[
        str | None,
        Field(
            min_length=1,
            max_length=64,
            description=(
                "The message you're replying to. In the main chat, the message goes into the "
                "thread under it, started now if there's none yet; in a thread, it's quoted there."
            ),
        ),
    ] = None
    new_thread: Annotated[
        bool,
        Field(
            description="Start a new thread of your own with this message. `reply_to` comes "
            "first, then this, then `thread`."
        ),
    ] = False
    done: Annotated[
        str | None,
        Field(
            min_length=1,
            max_length=64,
            description="The Done entry this message replies to, such as a correction.",
        ),
    ] = None

    @model_validator(mode="after")
    def _says_something(self) -> Self:
        if _blank.fullmatch(self.text) and not self.attachments:
            message = "A message needs text or an attachment."
            raise ValueError(message)
        return self


class NewThread(Model):
    title: Annotated[str, Field(min_length=1, max_length=80)]


class ThreadEdit(Model):
    model_config = Model.model_config | {
        "json_schema_extra": {
            "description": "A new name, a new state, or both.",
            "anyOf": [
                {"required": ["state"], "properties": {"state": {"not": {"type": "null"}}}},
                {"required": ["title"], "properties": {"title": {"type": "string"}}},
            ],
        }
    }

    # Why: FastAPI validates a body after parsing its JSON, where strict mode wants an enum member,
    # not the string JSON carries.
    state: Annotated[ThreadState | None, Field(strict=False)] = None
    title: Annotated[
        str | None,
        Field(
            max_length=60,
            pattern=_words,
            description="Its new name, one to five words.",
        ),
    ] = None

    @model_validator(mode="after")
    def _changes_something(self) -> Self:
        if self.state is None and self.title is None:
            message = "Say what changes: state, title or both."
            raise ValueError(message)
        return self


class MoveMessage(Model):
    thread: Annotated[
        str | None,
        Field(
            min_length=1,
            max_length=64,
            description="The thread to move it into. Left out, it moves back to the main chat.",
        ),
    ] = None


class ThreadsRead(Model):
    """Every open thread, then done ones newest first, a page at a time."""

    threads: tuple[Thread, ...]
    more: Annotated[bool, Field(description="Whether older done threads exist.")] = False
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
