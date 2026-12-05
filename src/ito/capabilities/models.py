from enum import StrEnum
from typing import Annotated, Literal

from pydantic import Field

from ito.core.models import Model, Moment


class CapabilityState(StrEnum):
    """Off, working, or needing you (a password that stopped working, say)."""

    OFF = "off"
    ON = "on"
    NEEDS_YOU = "needs_you"


class SetupField(Model):
    key: str
    label: str
    secret: bool = False
    placeholder: str | None = None
    optional: bool = False


class Capability(Model):
    """Something Ito can be connected to, such as your iCloud mail, calendar and contacts."""

    id: str
    title: str
    summary: str
    state: CapabilityState
    fields: tuple[SetupField, ...]
    detail: str | None
    since: Moment | None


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
