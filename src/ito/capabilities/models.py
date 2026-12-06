from enum import StrEnum
from typing import Annotated, Literal

from pydantic import Field

from ito.core.models import Model, Moment


class CapabilityState(StrEnum):
    """Off, working, or needing you (a password that stopped working, say)."""

    OFF = "off"
    CONNECTING = "connecting"
    ON = "on"
    NEEDS_YOU = "needs_you"


class CapabilityKind(StrEnum):
    """A domain of your life, such as your mail and calendar, or one of Kumo's hands."""

    DOMAIN = "domain"
    HAND = "hand"


class FieldKind(StrEnum):
    """How a setup field is filled: typed, typed once and never shown, picked, or a folder."""

    TEXT = "text"
    SECRET = "secret"
    CHOICE = "choice"
    FOLDER = "folder"


class SetupOption(Model):
    value: str
    label: str


class SetupField(Model):
    """One thing setting up a capability asks for, and whether a value is saved for it."""

    key: str
    label: str
    kind: FieldKind = FieldKind.TEXT
    secret: Annotated[bool, Field(description="The same as kind secret.")] = False
    help: Annotated[
        str | None, Field(description="A line under the field; numbered lines are steps.")
    ] = None
    placeholder: str | None = None
    optional: bool = False
    options: Annotated[tuple[SetupOption, ...], Field(description="A choice's options.")] = ()
    value: Annotated[
        str | None, Field(description="The value saved; never a secret's, which isn't sent back.")
    ] = None
    set: Annotated[bool, Field(description="Whether a value is saved, secrets too.")] = False


class Capability(Model):
    """Something Ito can be connected to, such as your iCloud mail, calendar and contacts.

    One with `signs_in` connects through its provider's sign-in: POST its connect, show the code,
    and it turns on once approved.
    """

    id: str
    kind: CapabilityKind
    title: str
    summary: str
    symbol: Annotated[str | None, Field(description="An SF Symbol name for its row.")]
    hosts: Annotated[tuple[str, ...], Field(description="The hosts it reaches.")]
    folders: Annotated[
        tuple[str, ...], Field(description="The folders it uses, in Ito's home on the server.")
    ]
    state: CapabilityState
    signs_in: bool
    fields: tuple[SetupField, ...]
    detail: str | None
    since: Moment | None


class SignIn(Model):
    """A code to enter at the provider's address, on any device, before it runs out."""

    code: str
    url: str
    expires_at: Moment


class CapabilitiesRead(Model):
    capabilities: tuple[Capability, ...]
    cursor: int


class Setup(Model):
    """What a capability's setup asks for, by field key."""

    values: Annotated[dict[str, Annotated[str, Field(max_length=500)]], Field(max_length=10)]


class CapabilityChange(Model):
    id: int
    at: Moment
    kind: Literal["capability"] = "capability"
    op: Literal["put"] = "put"
    key: str
    value: Capability
