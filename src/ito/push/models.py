from enum import StrEnum
from typing import Annotated, Literal

from pydantic import Field

from ito.core.models import Model, Moment


class Environment(StrEnum):
    """Which of Apple's push services the app's token belongs to."""

    SANDBOX = "sandbox"
    PRODUCTION = "production"


class Device(Model):
    """A phone or Mac that gets notifications. Its push token is never shown again."""

    id: str
    environment: Environment
    registered_at: Moment


class DeviceRegistration(Model):
    token: Annotated[str, Field(min_length=8, max_length=200, pattern=r"^[0-9a-fA-F]+$")]
    environment: Annotated[Environment, Field(strict=False)]


class PushKind(StrEnum):
    """Why the server pushed. Apps show the text of a kind they don't know."""

    REPLY = "reply"
    FAILED = "failed"
    ASK = "ask"
    POST = "post"
    TAKEOVER = "takeover"
    MAIL_SENT = "mail_sent"
    DREAM = "dream"
    ISSUE = "issue"


class PushAsk(Model):
    id: str
    options: tuple[str, ...]


class Push(Model):
    """What a notification carries under `ito`, beside Apple's `aps` with the text to show.

    `aps.alert.body` is the text itself, in plain words; `aps.interruption-level` is
    `time-sensitive` for what may break through Focus.
    """

    kind: PushKind
    text: str
    thread: str | None = None
    thread_title: str | None = None
    turn: str | None = None
    message: str | None = None
    ask: PushAsk | None = None
    issue: str | None = None


class DevicePut(Model):
    id: int
    at: Moment
    kind: Literal["device"] = "device"
    op: Literal["put"] = "put"
    key: str
    value: Device


class DeviceDelete(Model):
    id: int
    at: Moment
    kind: Literal["device"] = "device"
    op: Literal["delete"] = "delete"
    key: str


type DeviceChange = Annotated[DevicePut | DeviceDelete, Field(discriminator="op")]
